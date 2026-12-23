package net.bichal.gradle

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class ModPackagingTest {

    @Test
    fun `maven ranges as Fabric version predicates`() {
        assertEquals(">=1.21 <1.21.7", ModPackaging.fabricRange("[1.21,1.21.7)"))
        assertEquals(">1.21 <=1.21.7", ModPackaging.fabricRange("(1.21,1.21.7]"))
        assertEquals("1.21.11", ModPackaging.fabricRange("[1.21.11]"))
        assertEquals(">=0.2.1", ModPackaging.fabricRange("[0.2.1,)"))
        assertEquals("*", ModPackaging.fabricRange("*"))
    }
}
